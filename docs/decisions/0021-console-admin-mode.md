# ADR 0021: Console admin mode: maintain Cosmos Semantic from the deployed console

- **Status:** accepted (2026-12-22)
- **Date:** 2026-12-22
- **Builds on:** [ADR 0018](0018-guided-onboarding.md) (guided onboarding, phase 2), [ADR 0012](0012-read-only-console.md) (read-only console), [ADR 0015](0015-azure-marketplace-managed-application.md) (Azure Marketplace)

## Context

After an Azure Marketplace deployment, the customer has a running instance and a console. Package 1.2.0 can connect several of their own databases (#271). Maintaining the instance still needs a terminal and a repository:

- **No place for the model.** The deployed instance serves either the bundled demo or an empty model. Its file system does not persist, and the image is fixed by the publisher. A model drafted with "Create my model" (DEC-108) can only be downloaded.
- **Editing is engineering work.** Changing a metric, a rule or an owner means editing YAML, running `cosmos validate` and opening a pull request.
- **The managed resource group is locked.** In a Managed Application the customer cannot edit the Key Vault or the Container App settings in the portal. The app's own managed identity can, so maintenance has to go through the app.

The maintainer asked for a user-friendly way to maintain Cosmos Semantic after the deploy: menus, tabs, code editing and dashboards. They chose to grow the console served at `/console` into an admin mode, rather than deploy a separate web app. ADR 0018 had already rejected a separate admin application: it would be a second product to deploy, secure and certify.

## Decision

**The console gets an admin mode.** Admins maintain the instance from the browser; everything they change is a draft that is validated, reviewed and published, never an edit to the live model. This is ADR 0018 phase 2, carried to the end.

### Who

- **Admin mode needs Microsoft Entra ID sign-in.** It is never available with `--allow-anonymous`, except on `localhost` for development.
- **Admins** are the subjects in `COSMOS_CONSOLE_ADMINS`, plus anyone holding the `Cosmos.Admin` app role of the instance's Entra ID application. The role lets a customer manage admins in Entra ID instead of in a deployment setting.
- **Everyone else** keeps the read-only console of ADR 0012.
- **Audit:** every admin action (draft, validation, publish, data source test, secret change) is written to the audit log with its subject, and shown in the admin area.

### What, in slices

| Slice | What the admin gets | Engine and deployment | Ships in |
| --- | --- | --- | --- |
| **A. Model home** | The published model survives restarts and new revisions. Admins publish a model from the console, see its versions, and roll back | A **model store** read at start-up and reloaded without restart. Options: a Git repository (GitHub or Azure DevOps; the token is a Key Vault secret), or an Azure Blob container with versioning in the managed resource group (managed identity, no secret). The wizard gets a "Model storage" choice; the default is Azure storage, so the deployment works with no Git | package 1.3.0 |
| **B. Admin shell** | An **Admin** entry in the console's menu, with tabs: Model, Data sources, Publishing, Activity. Non-admins don't see it | `/v1/admin/*` endpoints behind the admin check; the app role is read from the token | package 1.3.0 |
| **C. Model editor** | A code editor for the model files, with syntax highlighting, live validation (the same errors as `cosmos validate`, located on their lines), the `cosmos diff` summary against the published version (DEC-80), the rule tests, and form views for the common changes: rename, owner, description, labels in en and pt. **Publish** writes a new version (Azure storage) or opens a pull request (Git); with Git, the instance reloads when the pull request merges | Validation and diff run on the draft text in memory; nothing is written until publish | package 1.3.0 (editor + validate), 1.4.0 (forms) |
| **D. Data sources** | A list of the connected databases (name, type, host, database, user, schema, never a secret), a **Test connection** button, a catalog browser, **Create my model** from any of them, and a write-only form to **replace a password or connection string** | Replacing a secret writes a new version of that database's Key Vault secret with the app's identity, then restarts the revision. This needs "Key Vault Secrets Officer" on the deployment's own vault only. Adding or removing a database stays a redeploy (the wizard) in this ADR | package 1.4.0 |
| **E. Dashboards** | An admin overview: instance health, data source status, usage and cost per agent and per person, reconciliation failures, failing rule tests, pending drafts and pull requests | Reads what the engine already records (runs log, audit log, usage) | package 1.4.0 |

### Rules

These are ADR 0018's rules, made concrete.

- **Drafts:**
  - a draft is never live;
  - publishing runs `cosmos validate` and the rule tests, and refuses on a failure;
  - every published version can be rolled back.
- **Secrets:**
  - secrets are write-only: the console can replace one and never shows one;
  - they go to Key Vault, never to the model, a log, the browser's storage or a response.
- **Visibility:** the admin area shows only what the API already lets that admin see; row filters and personal-data refusals still apply.
- **Changes:** with Git as the model store, a change goes through the repository's own review (branch protection and required reviews); the console never pushes to the default branch. With Azure storage, the version history and the audit log are the review trail.
- **Languages:** English and Brazilian Portuguese, as everywhere in the console.

### Defaults decided now

The agent team decides these under ADR 0019 and records them here:

- **Default model store:** Azure storage. Git is recommended in the docs for teams that review in pull requests. It is the safer default for a customer who has just deployed from the Marketplace and may have no repository.
- **First Git providers:** GitHub and Azure DevOps over HTTPS with a token stored in Key Vault. A GitHub App comes later, if customers ask.
- **Secret replacement (slice D) is in scope.** Without it, a customer in a Managed Application could not rotate a password at all, because the managed resource group is locked.
- **Adding a database from the console is out of scope here.** It changes Key Vault references and Container App settings, which is what a redeploy already does safely. It can be a later ADR.

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| A separate admin web app in the same resource group | A second product to build, deploy, secure and certify, and a second sign-in surface. It would drift from the engine's version, and it would still have to change things through the instance's identity. ADR 0018 rejected it for the same reasons |
| Edit the live model in place | It gives up review, rollback and the evidence trail. A published number must be reproducible from a known model version |
| Keep maintenance in the CLI and Git only | It works for engineers, but it leaves the Marketplace customer with a running instance they can't maintain, and the locked managed resource group makes it worse |

## Consequences

- Slice A is the foundation: B to E are useful only once the published model has a home.
- The deployment template grows:
  - a storage account with versioning, and its role for the app's identity (slice A);
  - "Key Vault Secrets Officer" on the deployment's own vault (slice D).

  Each change keeps the offline package checks (DEC-70) and needs a new Partner Center package.
- The console grows from read-only views into an application with a code editor. The editor component is loaded only in the admin area, so the read-only console stays light.
- The Azure deploy video waits for package 1.2.0 (#271), not for this ADR.
