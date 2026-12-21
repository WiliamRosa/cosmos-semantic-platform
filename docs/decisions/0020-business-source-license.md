# ADR 0020: Business Source License 1.1 from version 0.7.0

- **Status:** accepted
- **Date:** 2026-12-21
- **Supersedes:** the license part of [ADR 0005](0005-open-core.md) (Apache 2.0 core)

## Context

Under ADR 0005 the core was Apache 2.0: any company could run Cosmos Semantic in production, sell it as a service or embed it in a product, without a license from the project. CosmosProof, the second product of Cosmos Data&AI, chose the Business Source License 1.1 instead ([CosmosProof ADR 0002](https://github.com/WiliamRosa/cosmosproof/blob/main/docs/decisions/0002-repository-license-and-cosmos-dependency.md)): the code stays public and free to read, change and evaluate, and production use by a company needs a commercial license.

On 2026-12-21 the maintainer decided that Cosmos Semantic follows the same model as CosmosProof.

## Decision

From version **0.7.0**, Cosmos Semantic is licensed under the **Business Source License 1.1**, with the same terms as CosmosProof:

| Parameter | Value |
| --- | --- |
| Licensor | Wiliam Rosa |
| Licensed Work | Cosmos Semantic, version 0.7.0 and later |
| Additional Use Grant | Production use for non-commercial purposes only: personal, academic research and teaching, non-profit organizations. Any other production use, including by or on behalf of a company, needs a commercial license (for example, through the Cosmos Semantic offer on the Azure Marketplace) |
| Change Date | 2030-12-21 (four years) |
| Change License | Apache License 2.0 |

Anyone may read, copy, modify and redistribute the code and use it outside production, so a company can evaluate it freely. Every version becomes Apache 2.0 on the Change Date.

| Question | Decision |
| --- | --- |
| Released versions | 0.1.0 to 0.6.0 were published under Apache 2.0 and stay under it; a license grant cannot be withdrawn. `LICENSE` and `NOTICE` say so |
| Contributions | Still welcome under the Developer Certificate of Origin. Contributions are licensed to the project under Apache 2.0 (inbound) and distributed as part of the BSL work (outbound), which Apache 2.0 allows; their notices are kept. No Contributor License Agreement is needed for that |
| Wording | Public material says **source-available**, never "open source", for Cosmos Semantic 0.7.0 and later. Historical posts and release notes are not rewritten |
| Packages | `pyproject.toml` declares `BUSL-1.1`; the PyPI page shows it from 0.7.0. The console's `package.json` too |
| Marketplace | The Azure Marketplace offer is the documented path to a commercial license, as in CosmosProof |

## Alternatives considered

| Alternative | Why not |
| --- | --- |
| Keep Apache 2.0 | Lets any company use and resell the product commercially without a license; the maintainer decided against it |
| A different license from CosmosProof's | Two models for one company's two products would confuse buyers and contributors |
| PolyForm Noncommercial | Forbids a company's evaluation too, and never converts to open source |

## Consequences

- Cosmos Semantic is no longer open source by the OSI definition from 0.7.0. Listings that require an OSI license may drop it; the MCP registry and PyPI accept any license.
- The README, the website, the LinkedIn page copy, the Marketplace listing and the agents' writing rules change to "source-available, BSL 1.1".
- CosmosProof, which depends on `cosmos-semantic`, is under the same licensor and license, so the dependency needs no change.
- This is not legal advice; the license should be reviewed by a lawyer before the first commercial sale.
