# 2026-12-01: Cosmos Data&AI and the launch of CosmosProof

Company announcement written by the maintainer (not by the social media agent): the page becomes Cosmos Data&AI, with two products, and CosmosProof is free on the Azure Marketplace.

## Post

Cosmos Semantic now has a sibling, and this page has a new name: Cosmos Data&AI.

We build products for data and AI teams that are asked for evidence, not guesses. Two of them today:

- Cosmos Semantic, the open-source semantic layer for AI agents: the same number on every database, with the proof in every answer.
- CosmosProof, new: Lakehouse FinOps for Azure Databricks.

Most data lakes keep paying for data nobody reads. Tables loaded once for a project that ended, copies of production kept "just in case", pipelines still feeding tables no report uses, personal data stored with no purpose. Nobody deletes them, because nobody can prove they are unused.

CosmosProof gives you that proof. It crosses Unity Catalog lineage with ADLS Gen2 storage activity, and only calls something unused when the evidence agrees. One map, three readings:

- Cost: tables, files and jobs nobody reads, with an estimated monthly cost.
- Risk: credentials and federated connections that exist with no real use.
- PII: personal data kept in tables nobody reads.

Every finding shows what was checked, what could not be seen and a confidence level, sealed with a proof hash. It is read-only, runs as a managed identity in your own subscription, and nothing is sent to us. The app runs inside your Databricks workspace, with your single sign-on.

CosmosProof is free on the Azure Marketplace:
https://marketplace.microsoft.com/en-us/product/cosmosdata.cosmosproof

Cosmos Semantic is there too:
https://marketplace.microsoft.com/en-us/product/cosmosdata.cosmos-semantic

More: https://cosmosdata.ai/proof/

#FinOps #AzureDatabricks #Databricks #DataGovernance #Lakehouse

## Sources

- What CosmosProof does, the three readings, read-only and in-tenant, evidence/confidence/proof hash, the app: CosmosProof `deploy/azure/marketplace/listing.md` and the site page `site/src/proof/index.html`.
- Free plan on the Azure Marketplace: the public listings above (publisher Cosmos Data, plan Free), checked 2026-12-01.
- Wording rules: Lakehouse FinOps (never "LakeOps"), PII (not a specific law), source-available (never "open source") for CosmosProof.

## Publish

**Published:** 2026-12-01 on the Cosmos Data&AI page, with `card.png`: https://www.linkedin.com/feed/update/urn:li:activity:7533504011761606656/

- **When:** after the page is renamed to Cosmos Data&AI (see `../../page.md`).
- **Attach:** `card.png` (1080×1350). Re-render `card.html` with `python marketing/linkedin/render.py marketing/linkedin/posts/2026-12-01-cosmosproof-launch`.
- After publishing, change this section to start with **Published:**.
