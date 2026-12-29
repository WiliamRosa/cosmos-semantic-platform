# Monday 2026-12-28: problem and solution, an AI agent that asks the warehouse too much

An agent that retries, loops or fans out can send hundreds of queries to the warehouse in minutes. Cosmos now limits queries per caller, and writes every refusal to the audit log.

## Post

Your AI agent is stuck in a retry loop at 2 a.m.

Each retry is another query. Nobody is watching, the warehouse bill keeps running, and the analysts who share that warehouse wait behind a bot.

The usual fix is a limit at the gateway, which knows nothing about who is asking or what they asked.

Cosmos Semantic now limits queries inside the semantic layer, per caller.

Set COSMOS_QUERY_RATE_LIMIT, for example 60/minute (also /second and /hour). It is off by default.

- Each caller, the subject of its API key or OIDC token, gets its own budget. REST and MCP share it, so an agent cannot get around the limit by switching channel.
- Over the limit, REST answers 429 with a Retry-After header. MCP tools answer a RateLimitError with retry_after_seconds, so a well-behaved agent knows when to try again.
- The refusal happens before anything is compiled or run: no query reaches your database.
- Every refusal is written to the audit log with its caller. You see which agent hit the limit, and when.

The limit sits next to the rest of the governance: row filters, personal-data protection, and an engine that only generates SELECT.

This is merged on main and ships in the next release.

Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Docs: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#security
Repository: https://github.com/WiliamRosa/cosmos-semantic-platform

Cosmos Semantic is source-available under the Business Source License 1.1.

#AIAgents #MCP #DataGovernance #SemanticLayer #DataEngineering

## Sources

- Per-caller query rate limit, `COSMOS_QUERY_RATE_LIMIT` (`60/minute`, also `/second` and `/hour`, off by default), per caller keyed by the API key or OIDC token subject, shared by REST and MCP: pull request #279 (DEC-158); `CHANGELOG.md`, `[Unreleased]`, "A per-caller rate limit on queries over REST and MCP"; [docs/architecture.md, Security](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/architecture.md#security), "Query rate limit (DEC-158)".
- REST answers 429 with `Retry-After`; MCP tools answer `RateLimitError` with `retry_after_seconds`: the same entries.
- Refusal before anything is compiled or run, and every refusal written to the audit log with its event and caller: the same entries.
- An engine that only generates SELECT: docs/architecture.md, Security, "Read only". Row filters and personal-data protection: the same Security section.
- "Ships in the next release": the change is under `[Unreleased]` in `CHANGELOG.md`; no release is announced here.
- License wording: README "License and contributing" and ADR 0020.
- Not claimed: any cost saving or incident figure, a limit across several replicas (each keeps its own buckets), and every open pull request.
- Site news: not added in this pack. The news section is now in `site/src/semantic/index.html`.

## Publish

**Published:** 2026-12-28 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Monday 2026-12-28, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-28-agent-rate-limit`.
- After publishing, change this section to start with **Published:**.
