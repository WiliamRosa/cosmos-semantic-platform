# Marketplace listing content (draft)

Draft copy for the Partner Center offer's "Offer listing" page. Everything here describes only what is implemented and verified in this repository (see the [README](../../../README.md), the [roadmap](../../../docs/roadmap.md) and [ADR 0015](../../../docs/decisions/0015-azure-marketplace-managed-application.md)); nothing is aspirational. Fill in the bracketed placeholders, then paste each field into Partner Center.

## Offer name

Cosmos Semantic

## Search results summary (short description, max 100 characters)

Semantic layer with a verifiable ontology: agents get the same number everywhere, with proof.

(99 characters)

## Summary (Azure portal)

Defines metrics, business rules and a bilingual glossary once, then serves them to AI agents over MCP and to BI tools, with evidence on every answer. Runs in your own Azure subscription.

## Description (long)

Partner Center's description editor drops anything that looks like an HTML tag, so the text below never uses angle brackets (a `<placeholder>` here once cut the description short and failed certification policy 100.1.3.1 on 2026-12-22). Check the end of the pasted text before submitting.


AI agents that write SQL over raw tables return numbers that look right and that nobody can explain: "revenue" has three definitions, "active customer" means 60 days to one team and 90 to another.

Cosmos Semantic defines metrics, business rules and concepts once, and serves them to AI agents over MCP instead of letting them guess SQL. Every answer carries the expanded formula, the rules applied, the row filters, the reference date and hashes, so a number can be reproduced, not just trusted.

**What this offer deploys**

This is a Bring-Your-Own-Azure-subscription offer. It deploys the source-available Cosmos Semantic server (REST API, MCP server, and a read-only console) as an Azure Container App inside your own subscription, alongside a Key Vault and a managed identity for secrets. You own, run and pay for the deployed resources directly; nothing is sent to the publisher.

**Capabilities**

- Multi-database: the same model runs unmodified on Databricks, Snowflake, Oracle, SQL Server, Postgres, MySQL, MariaDB, DuckDB, BigQuery and Trino.
- A bilingual (English/Portuguese) business glossary in SKOS, versioned business rules with owners and tests, and a knowledge graph linking metrics to the teams, systems and processes that depend on them.
- A native MCP server: agents find a concept, ask for a governed metric, and get deterministic SQL back, never raw table access.
- Every answer is auditable: formula, rule versions, applied policies, data source, `as_of` date, model and SQL hashes. `cosmos replay` reproduces a past answer exactly.
- Reconciliation against legacy SQL a team already relies on, with a diagnosed likely cause for each divergence.
- A read-only console (also in this deployment) for the people who decide rather than build: metric health, business processes as a graph, the full catalog in business words, every audited answer, and usage/cost per agent.
- Open, no lock-in: source-available (Business Source License 1.1; subscribing to this offer grants the commercial license for production use), with import from dbt, Power BI, Cube and Apache Ossie.

**Your data**

Start with the bundled demo, or connect up to five of your own databases in the same deployment: PostgreSQL, Azure SQL Database and SQL Server, MySQL and MariaDB, Oracle, Snowflake, Databricks and Trino. Enter a host and a login, or paste the connection string you already have (JDBC, ADO.NET or native). Every password and connection string is stored in the deployment's own Key Vault.

**Identity**

Authenticates every API and MCP call against your own Microsoft Entra ID tenant. No separate user database, no credentials held by the publisher.

**Getting started**

After deployment, open the managed application in the Azure portal: its Outputs list `consoleUrl`, the address of the console. See the [quickstart](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md) for defining your own semantic model, and the [documentation](https://github.com/WiliamRosa/cosmos-semantic-platform/tree/main/docs) for connecting a real data source and Microsoft Entra ID.

## Search keywords (max 3)

- semantic layer
- MCP
- metrics governance

## Categories

- AI + Machine Learning
- Analytics

## Industries

- (none specific; horizontal data/AI tooling)

## Useful links

- Documentation: https://github.com/WiliamRosa/cosmos-semantic-platform/tree/main/docs
- Live demo of the console: https://wiliamrosa.github.io/cosmos-semantic-platform/
- Source code (source-available, BSL 1.1): https://github.com/WiliamRosa/cosmos-semantic-platform
- Quickstart: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/quickstart.md

## Support contact

- **[ FILL IN: support email, e.g. support@cosmosdata.ai ]**
- Issues are also tracked publicly: https://github.com/WiliamRosa/cosmos-semantic-platform/issues

## Engineering contact (internal, Partner Center only, not shown publicly)

- **[ FILL IN ]**

## Privacy policy URL

- **[ FILL IN once privacy-policy.md (this folder) is published at a stable URL ]**

## Terms of use URL

- **[ FILL IN once terms-of-use.md (this folder) is published at a stable URL ]**

## Screenshots

Five PNGs at 1280x720 in `screenshots/`, captured from the public console demo on 2026-11-21:

1. `01-overview.png` — Overview: metric health, governed metrics, business rules and glossary at a glance.
2. `02-processes.png` — Business processes as a graph, colored by health, with owners and dependent metrics.
3. `03-catalog.png` — The catalog: every metric, measure, rule and concept in business words, searchable.
4. `04-answers.png` — Audited answers: every number an agent received, with the formula, rules and reproduction fingerprint.
5. `05-usage.png` — Usage and estimated cost per metric and per agent, from the audit log.

## Still needed (not drafted here)

- **Logo(s)**: done — [`marketing/brand/png/cosmos-semantic-icon-48.png`](../../../marketing/brand/png/cosmos-semantic-icon-48.png) (small) and [`cosmos-semantic-icon-216.png`](../../../marketing/brand/png/cosmos-semantic-icon-216.png) (large), from the [brand kit](../../../marketing/brand/README.md).
- **Video** (optional): not created.
- A final decision on the publisher display name shown to customers (the CosmosData business entity, per the Partner Center enrollment in progress).
