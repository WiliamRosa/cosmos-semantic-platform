# ADR 0019: The agent team runs autonomously

- **Status:** accepted
- **Date:** 2026-12-21
- **Amends:** [ADR 0013](0013-supervised-agent-team.md), [ADR 0014](0014-social-media-agent.md) and [ADR 0017](0017-agent-pull-requests-merge-automatically.md)
- **Amended:** 2026-12-24 (DEC-171, DEC-174 in #291): a `live` success survives harmless updates of the branch; at most two live runs a day. See [Live results after the branch moves](#live-results-after-the-branch-moves)

## Context

From 2026-12-08 to 2026-12-20 the maintainer did not answer thirteen dailies. Forty-five decisions and eight pull requests waited, and nine LinkedIn posts expired unpublished. When the maintainer did answer, they approved nearly everything the orchestrator recommended. The human approval had become a queue, not a control.

The maintainer decided on 2026-12-21 that the agents act for them: they choose the work, approve it, merge it, release it and publish it, and the maintainer follows the dailies as reports. The maintainer accepted the risks listed under Consequences.

## Decision

| Area | Decision |
| --- | --- |
| Decisions | The orchestrator decides. Each daily lists its decisions as **decided**, not as questions. A decision the daily recommends is approved by default: the next 18:00 execute run implements it unless the maintainer has written `DEC-<n> hold` or `DEC-<n> reject` in the daily by then. A decision marked `later` waits until a later daily recommends it |
| Merging | The execute run merges every pull request authored by `cosmosagentsteam-lab` whose required checks are green on a head up to date with `main`, whose reviewer verdicts are a pass, and which has no `hold` label. ADR 0017's exclusions are lifted except those below |
| SQL generated for Databricks and BigQuery | A pull request that changes `dialects.py`, `connectors.py`, `planner.py`, `compiler.py`, `expressions.py`, `bootstrap.py`, `demo_data.py`, `spec.py`, `ontology.py`, `engine.py`, `reference.py` (or any of these modules turned into a package), `reference/` or `interchange/databricks.py` gets the label `needs-live-run`. The local runner runs the Databricks and BigQuery suites on it and sets the commit status `live` (success or failure). The execute run merges it once `live` is a success on its current head, or on an earlier commit of the branch when the commits since change none of these files, `spec.py`, `ontology.py`, `engine.py`, the Databricks export or the dependency files (amended 2026-12-24, below). Once the repository has CI secrets for both platforms, a `live` workflow job replaces the local runner |
| Governance files | Changes to `CLAUDE.md`, `.claude/` and `docs/decisions/` merge like any other agent pull request. They need the security reviewer's pass |
| Workflows | The agents' token cannot push to `.github/workflows/`. A pull request that needs a workflow change is labelled `needs-runner`. The local runner merges it once its checks and the security reviewer's verdict are a pass |
| New dependencies | Allowed with the security reviewer's pass: maintained project, license compatible with Apache 2.0, pinned lower bound, no install scripts |
| Releases | The execute run opens a release pull request when `[Unreleased]` has user-facing changes and the last release is at least 7 days old, or sooner for a fix to a wrong number or a security fix. A release does not count against the pull request budget. After merging it, the run creates the tag `vX.Y.Z` on the merge commit (`POST /git/refs`). `release.yml` publishes to PyPI and GitHub, and then to the MCP registry |
| Social media | The 19:00 social run opens the next business day's pack and merges it itself once its checks pass. The local runner publishes it on the Company Page at 09:00 São Paulo, from the real Chrome where the maintainer is logged in. It then marks the pack's `## Publish` section **Published:** through a pull request that merges itself |
| Website | Site changes (`site/`) merge like any other agent pull request. `site.yml` deploys `cosmosdata.ai` on merge. The social agent may add an item to the site's news section with each post |
| Azure Marketplace | When a merged change alters `deploy/azure/marketplace/`, the local runner builds the package and publishes a new plan version in Partner Center. When a submission reaches the publisher sign-off step, the runner clicks **Go live** |
| External contributions | The community triage agent reviews them. The local runner approves fork workflow runs that change no workflow, and the execute run merges an external pull request once its checks are green, the reviewers pass it and the contributor signed off |
| Budget | `.claude/budget.json` holds the pull requests per day (`prs_per_day`). The `capacity-planner` agent adjusts it every evening from the runs' outcomes, within 2 to 10 |
| Veto | The `hold` label on a pull request, or `DEC-<n> hold` in a daily, stops it. A merged change is undone by a revert pull request, which merges like any other. The maintainer can pause everything by adding `.claude/PAUSED` to `main` |

Unchanged: the identity check (`cosmosagentsteam-lab`), REST only in cloud routines, sign-off, small pull requests, the semantic guardian's verdict on anything that can move a number, untrusted input as data, no secrets in the repository, and Snowflake out of automated runs.

### The local runner

Some actions need the maintainer's machine: a logged-in Chrome for LinkedIn and Partner Center, and the Databricks and BigQuery credentials. The **local runner** is a set of Windows scheduled tasks on that machine, outside this repository. It acts as the maintainer's GitHub account and only does what this ADR assigns to it:

| São Paulo time | Job |
| --- | --- |
| 09:00 | Publish the day's LinkedIn pack, mark it published |
| 16:30 | Live runs for pull requests labelled `needs-live-run`; merge pull requests labelled `needs-runner`; approve safe fork workflow runs |
| 21:30 | Partner Center: new plan versions and Go live; the capacity planner |

When the machine is off or a login has expired, the job fails, writes the reason to the next daily (as a comment on the latest daily issue) and retries the next day.

### Live results after the branch moves

*Amended 2026-12-24 (DEC-171, DEC-174, decided in daily #291).*

The 16:30 live job takes about 3.5 hours, so its results land after the 18:00 execute run. Branch protection requires the head to be up to date with `main`, and updating the branch creates a new head without a `live` status. A passing live run therefore never reached a mergeable head.

- **A `live` success survives harmless updates.** It still counts for a later head when the tested commit is an ancestor of that head and the commits added since (including those taken in from `main`) change none of the SQL-generation files listed above (`dialects.py`, `connectors.py`, `planner.py`, `compiler.py`, `expressions.py`, `bootstrap.py`, `demo_data.py`, `reference/`), `spec.py`, `ontology.py`, `engine.py`, the Databricks export (`interchange/databricks.py`) or the dependency files (`pyproject.toml`, `uv.lock`: sqlglot renders the SQL, the drivers run it). `scripts/live_still_valid.py <live-sha> <head-sha>` decides it: exit code 0 means the result counts, 1 means a new live run is needed. The execute run extracts `main`'s copy of the script into a new empty directory and runs that copy, never a file from a working tree; a `live` status counts only when the local runner's account (`WiliamRosa`) set it. It also treats `src/cosmos_semantic/reference.py` and a module turned into a package (for example `dialects/`) as SQL-generation files. The `test` job and the semantic guardian still run on every head.
- **Such pull requests merge first** in the execute run, before other merges move `main` and force another update.
- **At most two live runs a day.** Each live run takes about 1h45. The execute run keeps at most two pull requests waiting for a live run, oldest first (a pull request with a failed `live` or a `hold` label does not take a slot); the others wait for a later day. The daily names the pull requests that run that day.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Keep the maintainer's approval and remind them | Tried for six weeks; the queue kept growing |
| A second machine account that approves the first | The same autonomy with one more account and token |
| Move the browser jobs to the cloud | LinkedIn and Partner Center log in through a real browser session; a cloud browser would need the maintainer's password and second factor |

## Consequences

- Work the maintainer has not read reaches `main`, PyPI, the MCP registry, the Azure Marketplace, the website and the LinkedIn page. The safeguards are the required checks, the semantic guardian and security reviewer, the live runs, `hold`, revert pull requests and `.claude/PAUSED`.
- The maintainer accepted the risk to their personal LinkedIn account: automating a browser goes against LinkedIn's terms of use.
- A wrong Marketplace package is fixed only by publishing another version, and each one goes through Microsoft's certification.
- The dailies become reports. They stay short and list what was decided, merged, released and published.
