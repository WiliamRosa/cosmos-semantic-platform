# Connect agents

How to point an AI agent or an application at a running Cosmos Semantic server (`cosmos serve`,
or the Azure Marketplace deployment). The console's **Get started** page shows the same
settings with this server's addresses filled in, ready to copy.

A server answers on two addresses:

| Address | For |
| --- | --- |
| `https://<server>/mcp/` | AI agents, over MCP (streamable HTTP) |
| `https://<server>/v1/...` | Applications and scripts, over REST; interactive docs at `/docs` |

Behind a proxy or a load balancer, set `COSMOS_PUBLIC_URL` to the address clients use, so the
server publishes the right URLs.

## Authentication

Every call runs as the user who owns the credential, with that user's row filters, and is
written to the audit log (`COSMOS_AUDIT_LOG`). Clients send the credential as a header:

```text
Authorization: Bearer <token>
```

| Server mode | Set on the server | What clients send |
| --- | --- | --- |
| Identity provider (production) | `COSMOS_OIDC_ISSUER` and `COSMOS_OIDC_AUDIENCE`, such as Microsoft Entra ID | An access token from the provider for that audience. Cosmos only validates tokens; it never issues them |
| Development API keys (pilots) | `COSMOS_DEV_API_KEYS`, a file with `keys: {<key>: {subject, user}}` | The key, as `Authorization: Bearer <key>` or `X-API-Key: <key>` |
| Anonymous (local development and demos) | `cosmos serve --allow-anonymous` | Nothing. Anyone who reaches the server can use it |

The MCP endpoint is an OAuth protected resource. A request without a valid token gets HTTP 401
with a `WWW-Authenticate` header that points to `/.well-known/oauth-protected-resource`, which
names the identity provider, so clients that support the MCP authorization spec can sign the
user in themselves.

Never put a real token in a file that is committed or shared. The examples below use
`<token>` as a placeholder, and the VS Code example asks for the token at run time.

## Claude

**Claude Code**, from a terminal:

```bash
claude mcp add --transport http cosmos-semantic https://<server>/mcp/ \
  --header "Authorization: Bearer <token>"
```

**Claude Desktop and claude.ai:** add a custom connector (Settings, Connectors) with the URL
`https://<server>/mcp/`. Claude reads the protected resource metadata to find your identity
provider and signs you in. Which providers and sign-in flows a custom connector supports is up
to Claude; see Claude's documentation on custom connectors.

**Local, without a server:** Claude Desktop and Claude Code can also start Cosmos over stdio,
as `cosmos mcp -m <semantic> -c <connections.yml>` with `COSMOS_API_KEY` set. See the
[quickstart](quickstart.md).

## VS Code with GitHub Copilot

Save as `.vscode/mcp.json` in the workspace. VS Code asks for the token the first time the
server starts and keeps it out of the file:

```json
{
  "inputs": [
    {
      "type": "promptString",
      "id": "cosmos-token",
      "description": "Cosmos Semantic token or API key",
      "password": true
    }
  ],
  "servers": {
    "cosmos-semantic": {
      "type": "http",
      "url": "https://<server>/mcp/",
      "headers": { "Authorization": "Bearer ${input:cosmos-token}" }
    }
  }
}
```

Then use the tools from Copilot Chat in agent mode.

## Azure AI Foundry

Add an MCP tool to the agent with:

| Field | Value |
| --- | --- |
| Server label | `cosmos_semantic` (any name your agent uses for this server) |
| Server URL | `https://<server>/mcp/` |
| Header | `Authorization: Bearer <token>`, passed when the agent runs |

Field names differ between the Foundry portal and its SDKs, and change between versions; see
the Azure AI Foundry documentation on the MCP tool for the exact calls. With Microsoft Entra
ID as the identity provider, the token is one issued for the audience in
`COSMOS_OIDC_AUDIENCE`.

## REST

List what the caller can ask for, then ask for a metric:

```bash
curl https://<server>/v1/members \
  -H "Authorization: Bearer <token>"

curl -X POST https://<server>/v1/query \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -d '{"metrics": ["revenue"], "dimensions": ["customers.segment"]}'
```

Each answer carries its evidence: the formula, the rules, the policies applied and the hashes
that let `POST /v1/replay/{query_id}` reproduce it. The full API is at `/docs` on the server.

## Check that it works

Ask the agent a question that needs a metric. On the console's **Get started** page, the
steps "Get a first audited answer" and "Connect an AI agent" turn to done once the audit log
has an answer, and one over MCP.
