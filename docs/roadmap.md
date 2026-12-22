# Roadmap

**Status on 2026-11-13:** phases 0 to 3 are implemented; phase 4 (connected BI and managed product) is paused, with the Ossie and Cube exports started. The 18 basic and 24 advanced reference queries return the same result as hand-written SQL, and 80 random requests return identical numbers, on every database the cross-database test finds: DuckDB, Postgres, SQL Server, MySQL, MariaDB, Oracle, Databricks and Snowflake. CI runs the first six (DuckDB and five containers: Postgres, SQL Server, MySQL, MariaDB, Oracle). Databricks runs weekly and when SQL generation, dialects, connectors or the bootstrap change, and Snowflake runs on the maintainer's trial account (ADR 0013). The 2 synonym-only questions resolve through the glossary. Databricks validation (gates 1 and 2) passed on 2026-11-02 on a serverless SQL warehouse. Cube import moved into phase 1, with an equivalence test: the imported model returns the same numbers as the native one.

Durations are estimates for one person and must be recalibrated at the end of each phase. Project rule: one differentiator per phase, beyond the core.

## Phase 0: foundation (3–4 weeks) — done

- v1 authoring format specification (`version: 1`), with a JSON Schema generated from the Pydantic models and the full [semantic model](semantic-model.md) example.
- A synthetic data generator (an e-commerce with customers, orders, items, payments and sellers, including a tax id, e-mail and a sensitive field; `en_US` by default, `pt_BR` with CPF for LGPD demos) and a set of 20 hand-written SQL reference queries.
- An Arrow connector interface, with ADBC by default and SQLAlchemy as the fallback.
- A planner prototype for simple single-model metrics, generating SQL for Postgres and Databricks.

**Exit criterion:** the prototype reproduces the single-model reference queries on Postgres and Databricks.

## Phase 1: MVP (14–16 weeks) — done

- Full planner: multi-hop inferred joins, the 4 metric types, per-grain aggregation to avoid row multiplication.
- Data sources: Postgres, Databricks and SQL Server.
- REST API and MCP server (`search_concepts`, `explain`, `list_members`, `query`, `show_sql`).
- Identity through an external OIDC provider (Entra ID first), with `user_context` mapping token claims; row filters and LGPD classification (`sensitivity`) as basic security.
- Import of dbt (latest and legacy specs), Ossie and Cube (static YAML) ([ADR 0007](decisions/0007-connectors-sources-identity-and-import.md)).
- **Phase differentiator: ontology.** SKOS glossary (concepts, synonyms, hierarchy, Portuguese and English labels) and business rules (`predicate`, `classification` with a decision table, `derived`) with an owner, an effective date and CI tests ([ADR 0006](decisions/0006-ontology-in-the-mvp.md)).
- CLI with `validate`, `test`, `query`, `sql`, `import`, `serve` and `mcp`, and CI validation.

**Exit criterion:** the 20 reference queries, including the ones that span models and use business rules, return the same result through REST, through MCP and through hand-written SQL, on the three data sources; and an agent correctly answers questions asked only with glossary synonyms.

### Reference queries

| Category | Queries |
| --- | --- |
| Fan-out: two measures at different grains (order, item, payment) | 4 |
| Simple metric and time grain | 3 |
| Multi-table join inferred from entities | 3 |
| Ratio and derived metrics | 3 |
| Dimension and business rule filters (`active_customer`) | 3 |
| Row filter from the token and masking of `personal` and `sensitive` data | 2 |
| Question asked only with glossary synonyms, through an agent | 2 |

An advanced suite of 24 more cases covers where databases disagree (integer division, integer averages, ISO weeks, null ordering, booleans, empty results), and a randomized test compares 80 requests across databases. TPC-H at a larger scale will cover performance. The Olist dataset is excluded because its license is non-commercial.

## Phase 2: verifiable numbers (6–8 weeks) — done

Redefined by [ADR 0008](decisions/0008-verifiable-numbers-as-phase-2-differentiator.md). Every item is validated on DuckDB, Postgres and SQL Server.

- **Phase differentiator: verifiable numbers.**
    1. **Evidence envelope** (done) on every REST, MCP and CLI answer: expanded metric definitions, rules with owner, effective date and test status, applied policies, data source, `as_of`, model and SQL hashes; `cosmos replay` re-runs an audited query.
    2. **Reconciliation v1** (done) (`cosmos reconcile`): a Cosmos metric against existing SQL, against a report's exported numbers (`--expected report.csv`, DEC-38), and model against model, with a diagnosis of the likely cause, proven against a "divergence zoo" of legacy SQL with classic mistakes.
    3. **Impact analysis** (done) (`cosmos impact`): what a change to a rule or metric affects, and who queried it according to the audit log.
    4. **Model bootstrap** (done) (`cosmos bootstrap`): a draft model from the database catalog, deterministic and without AI.
- Enablers: publish the open source core (Apache 2.0, contributions with DCO) — LICENSE, NOTICE, CONTRIBUTING and SECURITY ready, the repository is still private; remote MCP server with OAuth (protected resource metadata) — done; one-to-many dimensions (for example, order revenue by product category) — done, through a distinct bridge.

**Exit criterion:** reconciliation finds and explains every planted divergence on the three databases; replaying an audited query returns the same result and hashes; first external users run the open core with their own models.

## Phase 3: business context (8–10 weeks) — done

Redefined by [ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md): the connected BI and managed product phases are paused. Every item is validated on DuckDB, Postgres and SQL Server.

- **Phase differentiator: business context.**
    1. **Rule versions** (done): `history` on a rule; a query uses the version in effect on `rules_as_of` (default `as_of`); the evidence envelope names the version and its tests.
    2. **Usage and cost report** (done) (`cosmos usage`): per metric, rule, principal, channel and data source, from the audit log, with configurable rates per data source and the list of unused metrics.
    3. **Expanded knowledge graph** (done): teams, systems and processes linked to metrics, rules and models; impact grouped by owner, with source systems and affected processes; `explain` for teams, systems and processes; `cosmos graph` export (Mermaid, DOT, JSON).
    4. **Power BI import** (done) (`.bim` and TMDL): physical tables from the partitions, relationships as entities, simple DAX (aggregations, `DIVIDE`, `CALCULATE` with column filters, `TOTALYTD`/`QTD`/`MTD`, arithmetic) as measures and metrics, the rest as warnings; equivalence test on the three databases.
    5. **AI-assisted discovery** (done) (`cosmos suggest`): concepts with English and Portuguese labels, rules, metrics and descriptions from Claude with a strict JSON Schema; every suggestion compiled and, with a data source, run by the engine; accepted ones written to a separate YAML for review; sample values opt-in and never from sensitive columns.
    6. **Retail pack** (done) (`cosmos pack apply retail`): the e-commerce example as an industry pack, mapped onto a customer's tables by name (prefixes, `id` keys, `<entity>_<column>`, English and Portuguese synonyms, `--map` overrides), with dependent removals, every metric run on the source and an equivalence test on the three databases.

**Exit criterion:** a past number can be recomputed under the rule that was in effect and under today's rule; every metric can be traced to an owner, a system and its usage cost; a Power BI model imports with an equivalence test.

## Phase 4: connected BI and managed product — paused

- Ossie export with a round-trip test — done (`cosmos export ossie`: models, entities, dimensions, measures, metrics, row filters, sensitivity, the glossary, business rules with their versions, and business context). Cube export with a round-trip test — first five slices done (`cosmos export cube`: cubes, joins, dimensions, measures, simple, ratio and derived metrics, `grain_to_date` running totals of `sum` and `count` measures as `to_date` rolling windows, DEC-16, and row filters on dimensions and `$user` plus sensitivity as an `access_policy`, DEC-20, rolling windows in days over `sum`, `count`, `min` and `max` measures as `trailing` rolling windows, DEC-30, and offsets as multi-stage measures with `time_shift`, DEC-51); business rules next. dbt export with a round-trip test — first four slices done (`cosmos export dbt`: semantic models with entities, dimensions and measures, simple, ratio and derived metrics, rolling windows in days as MetricFlow `cumulative` metrics with `window`, DEC-25, `grain_to_date` running totals of `sum` and `count` measures with `period_agg: last`, DEC-31, and offsets as `offset_window`, DEC-36); policies and business rules next.
- Result cache.
- A Postgres-compatible SQL endpoint, for Power BI, Tableau and Excel.
- Control plane: editor, playground, connections, users.
- **Managed hosting on Azure — reframed, first slice done** ([ADR 0015](decisions/0015-azure-marketplace-managed-application.md)): not a self-run SaaS (still paused, same reasoning as ADR 0009), but an Azure Marketplace **Managed Application** offer, whose resources deploy and bill into the customer's own subscription. `deploy/azure/` has a working Dockerfile (`cosmos serve` plus the e-commerce example and a baked-in DuckDB dataset, no external database needed), a Bicep template (Container App, Key Vault, managed identity) that compiles cleanly (`az bicep build`, not yet deployed against a real subscription), and a one-step `createUiDefinition.json` wizard for Microsoft Entra ID wiring. The wizard's "Data source" step connects an instance to the customer's own PostgreSQL or Azure SQL Database, with the password as a Key Vault secret read through a Container Apps Key Vault reference; the instance then starts with an empty model for `cosmos bootstrap`. Not done: serving a reviewed model from the deployed instance, and the actual Partner Center listing, pricing and certification.

- **Guided onboarding — accepted** ([ADR 0018](decisions/0018-guided-onboarding.md), [comparison with Fabric IQ](product/fabric-iq-comparison.md)): a "Get started" page, a "Connect an agent" guide, a visual model map, and a data source step in the Azure wizard first; then generating a model in the UI and publishing it as a reviewed draft. The adoption package (DEC-104 to DEC-111, [details](product/fabric-iq-comparison.md#adoption-package-approved-2026-12-06)) adds readiness for agents with verified questions, trust badges, a visual "why this number?", an agent connection test, a "create my model" wizard, "view as", threshold alerts and a first-run demo choice.
- **Console admin mode — accepted** ([ADR 0021](decisions/0021-console-admin-mode.md)): maintain a deployed instance from the console, signed in with Microsoft Entra ID. In order: a model home that survives restarts (Azure storage by default, or Git), an Admin area with tabs, a model editor with live validation, diff and publish, data source tests and write-only secret replacement, and admin dashboards. Packages 1.3.0 and 1.4.0.

## On the radar

- Exporting the glossary as SKOS/RDF for data catalogs — done (`cosmos export skos`, `GET /v1/glossary`).
- More industry packs, only with validated demand.

Not planned: governance of agent actions (it changes the product from reading to acting).

## Decisions

- [x] Product name: Cosmos Semantic ([ADR 0005](decisions/0005-open-core.md)).
- [x] License: open core, with the core under Apache 2.0 ([ADR 0005](decisions/0005-open-core.md)); since 0.7.0, Business Source License 1.1 ([ADR 0020](decisions/0020-business-source-license.md)).
- [x] Trademark conflict with Azure Cosmos DB: name kept; repository `cosmos-semantic-platform`.
- [x] Connectors, data source order, identity and authoring format ([ADR 0007](decisions/0007-connectors-sources-identity-and-import.md)).
- [x] Phase 2 differentiator: verifiable numbers ([ADR 0008](decisions/0008-verifiable-numbers-as-phase-2-differentiator.md)).
- [x] Phase 3 differentiator: business context; connected BI and managed product paused ([ADR 0009](decisions/0009-business-context-as-phase-3-differentiator.md)).
- [x] Databricks validation (gates 1 and 2): passed on 2026-11-02 (serverless SQL warehouse, Unity Catalog).
- [ ] Free hosted edition limits and commercial pricing (to revisit later).
- [ ] Result cache technology (phase 4).
- [ ] Build the SQL endpoint, or keep export to Cube as the official BI path.
