# Wednesday 2026-12-23: release 0.8.0

Release post: Cosmos Semantic 0.8.0 is out, with several databases in one Azure deployment. The calendar theme (demo) gives way to the release (playbook: the next post is about it). The 0.7.0 post of 2026-12-22 is not repeated.

## Post

Cosmos Semantic 0.8.0 is out.

Your data rarely lives in one database. A governed metric layer that reaches only one of them leaves the rest to the old way: copy the definition, hope it matches.

This release lets the Azure deployment connect several of your own databases at once.

What is new:

- Up to five databases in one deployment, of any of seven types: PostgreSQL, Azure SQL Database / SQL Server, MySQL / MariaDB, Oracle, Snowflake, Databricks and Trino. The first one is the default source.
- Each by host and login, or by the connection string you already have: a JDBC URL, the ADO.NET string the Azure portal shows, or the native URI.
- The connection-string parser reads only the properties it knows and refuses any other by name. TLS stays on unless the string turns it off.
- Each password and connection string is stored as an Azure Key Vault secret, read through a Key Vault reference.
- The Azure image now ships the MySQL, Oracle, Snowflake, Databricks and Trino drivers, and a workflow publishes it to GHCR on every release tag.

Deployments of the previous package, with one database, keep working.

Install: pip install cosmos-semantic
Live demo: https://wiliamrosa.github.io/cosmos-semantic-platform/
Release notes: https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md

Cosmos Semantic is source-available under the Business Source License 1.1.

#SemanticLayer #DataEngineering #Databricks #Snowflake #AnalyticsEngineering

## Sources

All from [CHANGELOG](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/CHANGELOG.md), section `[0.8.0] - 2026-12-22` (release v0.8.0 published 2026-12-22; release PR #275, feature PR #271).

- Several databases per deployment, up to five, seven types, the first as default: "Azure Marketplace: several databases in one deployment" entry (#271).
- Host and login or connection string (JDBC, ADO.NET, native URI), the parser reading only known properties and refusing others by name, TLS kept on unless the string turns it off: the same entry.
- Key Vault secrets and Key Vault references: the same entry.
- Drivers in the image and the `image` workflow publishing to GHCR on every release tag: the same entry and the release summary; [deploy/azure/README.md](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/deploy/azure/README.md), step 2.
- Package 1.1.0 (one database) keeps working: the same entry.
- License wording: README "License and contributing" and [ADR 0020](https://github.com/WiliamRosa/cosmos-semantic-platform/blob/main/docs/decisions/0020-business-source-license.md).
- Not claimed: that Marketplace package 1.2.0 or 1.2.1 is live or certified (the `[Unreleased]` entry says certification of 1.2.0 failed two arm-ttk tests; 1.2.1 is not released), the Fresh badge entry under `[Unreleased]`, and every open pull request.
- Site news: not added, `site/src/index.html` has no news section on `main`.

## Publish

**Published:** 2026-12-23 on the Company Page by the local runner (ADR 0019).
- **Suggested time:** Wednesday 2026-12-23, 09:00 São Paulo.
- **Attach:** `card.png` (1080×1350). If it is missing, render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-23-release-0-8-0`.
- After publishing, change this section to start with **Published:**.
