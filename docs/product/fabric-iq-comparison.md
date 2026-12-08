# Cosmos Semantic and Microsoft Fabric IQ

A product note, written in December 2026, comparing Cosmos Semantic with Microsoft's ontology and semantic layer, **Fabric IQ** (the Ontology item). It says what is worth bringing into Cosmos, where Cosmos differs, and what the first-run experience should become now that Cosmos is offered on the Azure Marketplace. The plan that follows from it is [ADR 0018](../decisions/0018-guided-onboarding.md).

Fabric IQ's ontology is in preview and changes quickly. Every statement about it below comes from the sources at the end, and should be checked against the current Microsoft Learn pages before it is used in marketing.

## What Fabric IQ is

- **Ontology:** entity types, properties and relationships, bound to data in OneLake (lakehouse and eventhouse). It can be generated from an existing Power BI semantic model, and it reuses that model's measures instead of copying them. Queries are routed to the graph engine (GQL) or to the time-series engine (KQL).
- **Rules:** conditions on entities, including conditions over a time window, evaluated by Fabric Activator to raise alerts or trigger actions. The old ontology experience retires on 31 January 2027, and one source says the new experience does not yet connect rules to Activator directly.
- **Agents:**
  - an ontology agent that answers questions and edits the ontology in conversation, with a read-only "Plan mode";
  - an MCP endpoint per ontology, with two tools: list the entity types, and a natural-language search over the bound data;
  - a knowledge source for Azure AI Foundry agents.
- **Governance:**
  - the agent runs as the signed-in user, and the row-, object- and column-level security of the underlying data still applies;
  - definitions are reachable through a REST API, and Git integration for the ontology item is in preview;
  - Gartner reports RDF import and export.
- **Limits reported in the documentation:**
  - each conversation works on one ontology in one workspace;
  - generating from a semantic model needs Direct Lake mode and inbound public access on the workspace, and decimal columns come back as null;
  - new rows appear only after a manual refresh;
  - it needs a paid Fabric capacity (F2 or above) or Power BI Premium (P1 or above);
  - data outside Microsoft (Snowflake, Databricks, Postgres) must first reach OneLake through shortcuts or mirroring.

## Where Cosmos Semantic differs

| | Fabric IQ | Cosmos Semantic |
| --- | --- | --- |
| **Proof of a number** | Answers are grounded in the ontology; the documentation does not describe per-answer proof | Every answer carries evidence: `query_id`, `sql_hash`, the rules and row filters applied, and replay. Reconciliation against legacy SQL, and `explain_change` |
| **Same number on every database** | Not applicable: data goes through OneLake | Hand-written reference cases, the divergence zoo and a randomized cross-database test on every supported database |
| **Business rules** | Conditions that raise alerts or actions | Versioned rules (`history`, `rules_as_of`): a past number can be recomputed under the rule in effect at the time |
| **Where the data stays** | In OneLake, on a Fabric capacity | Queried in place on Postgres, SQL Server, MySQL, MariaDB, Oracle, Snowflake, Databricks, BigQuery, Trino and DuckDB |
| **Openness** | Fabric only, in preview | Apache 2.0 core, runs anywhere. It imports from Power BI, dbt, Cube, Databricks and Ossie, and exports to them |
| **Change control** | Edits apply in place; Git integration in preview | YAML in Git, pull requests, `cosmos validate --github` as a CI gate |
| **Agents** | MCP with two tools | MCP and REST: metrics, rules, impact, `explain_change`, reconciliation, audit, and usage and cost |

**In one sentence:** Fabric IQ gives agents context to operate inside Microsoft's platform; Cosmos makes sure the number an agent answers is right, is the same on every database, and comes with its proof. The two are complementary more than competing: Cosmos can be the governed source of metrics that Fabric and Foundry agents consume.

## What to bring into Cosmos

Ordered by value to users. The first three are planned in ADR 0018.

1. **A first-run experience in the console** (Fabric's ontology is visual from the first click):
   - a "Get started" page with real status;
   - a "Connect an agent" guide;
   - a visual model map.
2. **Cosmos as an MCP tool in Azure AI Foundry agents.** Foundry already consumes ontologies over MCP. A guide with a tested configuration puts Cosmos where Azure customers build agents, and it fits the Marketplace offer.
3. **Connect your own database when you deploy.** Fabric binds data from its UI; Cosmos's Azure offer today serves only the demo. The deployment wizard should take a database connection and keep the secret in Key Vault.
4. **Generate a model from a database or a Power BI model in the UI.** This is the counterpart of Fabric's "Generate ontology" button. `cosmos bootstrap`, `cosmos suggest` and `cosmos import powerbi` already do the work; the UI shows a draft and publishes it for review (ADR 0018, phase 2).
5. **Plan, then apply, for model changes.** Fabric's agent edits in place, with no undo per operation. In Cosmos, the agent or the form proposes a change, `cosmos diff` (DEC-80) shows what it does to metrics and owners, and a pull request (or a versioned draft) publishes it. Every change stays reviewed and reversible.
6. **Threshold alerts on metrics** in `cosmos check`, for example "daily revenue below X for 3 days", as an annotation or a webhook. They notify and never act: acting on other systems is not planned (see the [roadmap](../roadmap.md)).
7. **RDF/OWL export compatible with Fabric IQ**, extending `cosmos export skos`, so a Cosmos model can seed a Fabric ontology. Confirm first which format Fabric imports.
8. **Instance lookups for agents** ("show customer X, their orders and their metrics"), with row filters and evidence. Today the knowledge graph covers metadata only. This is medium risk, because it touches personal data.
9. **Reconciliation against Power BI:** prove that a Cosmos metric returns the same number as the DAX measure it replaces, through Power BI's `executeQueries` API. It needs a Power BI workspace, so it comes later.

Not worth copying now:
- time-series and eventhouse modelling;
- Activator-style automatic actions.

Both would move Cosmos from "reading with proof" to "operating".

## Adoption package (approved 2026-12-06)

A second look in December 2026 adds Power BI's **Prep data for AI** to the picture. It has three parts:
- an **AI data schema**, which chooses the tables and columns AI may see;
- **AI instructions**;
- **verified answers**, which tie common questions to a predefined visual.

Once all three are set, the semantic model can be marked **Approved for Copilot**. Fabric IQ also adds generating an ontology from a semantic model with one button, an agentic authoring experience, a visual graph explorer, and per-item permissions with versioning and health monitoring. Most of it is still in preview.

The maintainer approved this package of console improvements, outside the daily cap. Each item reuses an engine capability that Cosmos already has:

| DEC | What | Builds on |
| --- | --- | --- |
| DEC-104 | **Ready for agents:** a per-metric readiness score covering description, owner, synonyms, personal-data classification and example questions, with how to fix each gap. **Verified questions:** a question tied to a request, which becomes a reference case checked in CI and an example served to agents. A model with every check green is marked "approved for agents" | catalog, glossary, reference cases, MCP prompts (DEC-102) |
| DEC-105 | **Trust badges in the catalog:** verified, reconciled, fresh, owned, changed recently | reference cases, reconciliation, freshness (DEC-64), `cosmos diff` (DEC-80) |
| DEC-106 | **Why this number?** The evidence of an answer drawn as a chain: metric, measures, tables, rules with their version, row filters, `sql_hash`. Also "compare with the previous period" | evidence envelope, `explain_change` |
| DEC-107 | **Test the agent connection:** a button on "Connect an agent" that asks a sample question over MCP and shows the answer with its evidence, and downloadable configuration files | MCP, the "Connect an agent" guide |
| DEC-108 | **Create my model** wizard (ADR 0018 phase 2): connect, choose tables, see the draft on the model map, edit names and descriptions in a form, publish as a pull request. Also "Import from Power BI / dbt / Databricks" | `bootstrap`, `suggest`, the importers, the model map. Needs DEC-99 |
| DEC-109 | **View as** a user or role, for admins: the row filters, masked columns and agent denials that apply to them | row filters, policies. Needs DEC-99 |
| DEC-110 | **Threshold alerts** on metrics, by webhook or email. They notify and never act | `cosmos check` |
| DEC-111 | **Start without a database:** choose a demo (e-commerce or TPC-H) on first run, with a five-step guided tour | the bundled examples |

Unlike a verified answer in Power BI, which only steers DAX generation, a verified question in Cosmos is proved: it is a reference case, so a model change that breaks it fails CI.

## Sources

- [Fabric IQ overview](https://learn.microsoft.com/en-us/fabric/iq/overview)
- [Ontology overview](https://learn.microsoft.com/en-us/fabric/iq/ontology/overview)
- [Generate an ontology from a semantic model](https://learn.microsoft.com/en-us/fabric/iq/ontology/concepts-generate)
- [Use rules with Fabric Activator (old experience)](https://learn.microsoft.com/en-us/fabric/iq/ontology/old-experience/how-to-use-rules)
- [Use the ontology agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-use-ontology-agent)
- [Privacy and compliance FAQ for the ontology agent](https://learn.microsoft.com/en-us/fabric/iq/ontology/resources-privacy-compliance-faq)
- [Connect agents to Fabric with Fabric IQ (Microsoft Foundry)](https://learn.microsoft.com/en-us/azure/foundry/agents/how-to/tools/fabric-iq)
- [Create an ontology agent in Foundry IQ](https://learn.microsoft.com/en-us/fabric/iq/ontology/how-to-create-agent-foundry-iq)
- [From insight to action: bringing Fabric Activator into Ontology with Rules](https://blog.fabric.microsoft.com/en-US/blog/from-insight-to-action-bringing-fabric-activator-into-ontology-with-rules/)
- [Gartner First Take: Microsoft Fabric IQ](https://www.gartner.com/en/insights/gartner-first-takes/microsoft-fabric-iq)
- [Atlan: What is Microsoft Fabric IQ](https://atlan.com/know/microsoft-fabric/what-is-fabric-iq/)
- [Kanerika: Fabric Ontology](https://kanerika.com/blogs/fabric-ontology/)
- [Prepare your data for AI (Power BI)](https://learn.microsoft.com/power-bi/create-reports/copilot-prepare-data-ai)
- [Fabric data agent with semantic models](https://learn.microsoft.com/fabric/data-science/data-agent-semantic-model)
- [Forrester: Microsoft FabCon 2026](https://www.forrester.com/blogs/microsoft-fabcon-2026-enterprise-ai-needs-a-governed-context-layer-not-just-data/)
- [Fabric IQ roadmap (Directions on Microsoft)](https://www.directionsonmicrosoft.com/roadmaps/ref/fabric-iq-roadmap/)
