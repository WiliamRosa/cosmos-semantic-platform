# ADR 0018: Guided onboarding: the UI guides and drafts, Git stays the source of truth

- **Status:** accepted (2026-12-05)
- **Date:** 2026-12-05
- **Amends:** [ADR 0012](0012-read-only-console.md) (read-only console)

## Context

Cosmos Semantic is offered on the Azure Marketplace ([ADR 0015](0015-azure-marketplace-managed-application.md)). A customer who deploys it gets a running server and a console, but:

1. **The image serves only the demo.** The e-commerce example runs on a bundled DuckDB, and connecting the customer's own database means editing `connections.yml` and rebuilding the image.
2. **The console shows but does not guide.** It shows health, catalog, answers, processes and cost (ADR 0012), but it never says what to do first. Creating a model, connecting data and connecting an agent happen only in the CLI.
3. **Nothing marks a first step.** After deployment there is no checklist and no "do this now".

Competing semantic layers are visual from the first click. Microsoft Fabric IQ, for example, generates an ontology from an existing model with one button, shows it as a graph, and lets an agent edit it in conversation ([comparison](../product/fabric-iq-comparison.md)). Its edits apply in place. Cosmos's value is the opposite: every change is reviewed, and every number carries its proof. The UI must not give that up.

## Decision

**The UI guides and drafts; the model stays as code.** Every change the UI makes is a draft that a person reviews and publishes. Behind the UI, Git (or versioned files, for customers without Git) remains the source of truth, and the engine's checks run as they do today.

| Phase | What | ADR 0012 |
| --- | --- | --- |
| **1. Guide** | A **"Get started"** page with a checklist computed from the server's real state: data source, model, identity, first answer, agent connected, checks, ownership. A **"Connect an agent"** guide with copy-paste configuration for Claude, VS Code with GitHub Copilot, Azure AI Foundry and REST. A visual **model map** of models, joins, metrics and rules. In the Azure deployment wizard, an optional **"Data source"** step that stores the database secret in Key Vault | Fits it: read-only, plus the deployment template |
| **2. Draft and publish** | **"Generate a model"** from the connected database or a Power BI model: the console runs `cosmos bootstrap`, `cosmos suggest` or `cosmos import powerbi`, shows the draft, and lets the user rename and assign owners in forms. **"Review and publish"** instead of "save": the draft becomes a pull request (GitHub or Azure DevOps) with the `cosmos diff` summary (DEC-80), or a new version in Azure storage with history and rollback | Amends it: the console writes drafts, never the published model |
| **3. Converse** | An agent in the console that works plan-then-apply: the user asks for a change, the agent shows the YAML and its diff, and the user approves. Threshold alerts on metrics, set in a form, that notify and never act | Amends it, as in phase 2 |

Rules for every phase:
- **Credentials:**
  - credentials go to a secret store (Key Vault in Azure), never into the model, a log or the browser;
  - the console never shows a stored secret back.
- **Visibility:**
  - the UI shows only what the signed-in user may already see through the API;
  - row filters, personal-data refusals and admin-only views are unchanged.
- **Drafts:**
  - a draft is never live until it is published;
  - publishing runs `cosmos validate`, and in phase 2 also the rule tests.
- **Languages:** strings are in English and Brazilian Portuguese, as in ADR 0012.

## Open questions for the maintainer

Questions 1 and 3 were answered on 2026-12-05, when the ADR was accepted, and question 2 on 2026-12-06:

1. **Where the customer's model lives in Azure** in phase 2: **both.** The customer's Git repository is the recommended option, because it is best for governance. Versioned Azure storage is the fallback for teams without Git.
2. **Open core:** ADR 0012 kept "editing with approval flows" as a candidate for a commercial edition. **Answered on 2026-12-06: split.**
   - **Apache 2.0 core:** phase 2, which generates a model in the UI and publishes it as a reviewed draft (a pull request or a versioned file). This is what gets a new customer started, and both Marketplace offers are free today, so it stays open.
   - **Candidates for a commercial edition, decided later:** approval flows with roles (who proposes, who approves), several teams and projects, audit retention, and phase 3 (plan-then-apply in conversation).
3. **Sign-in:** **yes.** Phase 2 writes on the user's behalf, so browser OIDC sign-in (Microsoft Entra ID), which ADR 0012 deferred, is a prerequisite of phase 2.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Keep the console read-only and improve the docs | The docs already exist, and customers still get lost. Phase 1 is cheap, and the Marketplace makes the first hour decisive |
| A full editor that saves straight to the live model | It gives up review, rollback and the evidence trail that set Cosmos apart, and competes with Git as the source of truth |
| A separate admin application | A second product to deploy and secure. The console is already served by `cosmos serve` and shares its authentication |

## Consequences

- Phase 1 can start at once: it is read-only, apart from the Azure template, which has offline checks (DEC-70).
- Phases 2 and 3 start only after this ADR is accepted and the open questions are answered.
- The Azure data source step needs the maintainer's live deployment test before the Partner Center package is updated.
