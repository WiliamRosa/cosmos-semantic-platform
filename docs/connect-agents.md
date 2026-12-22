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
| Anonymous (local development and demos) | `cosmos serve --allow-anonymous`, or `cosmos serve --demo ecommerce` | Nothing. Anyone who reaches the server can use it. On `127.0.0.1` or `localhost` (always `127.0.0.1` with `--demo`) the server answers only a `Host` of `127.0.0.1` or `localhost`, so connect by one of those names |

When the server sets `COSMOS_QUERY_RATE_LIMIT` (such as `60/minute`, DEC-158), each user runs at
most that many queries; past it, the tools `query`, `dimension_values`, `explain_change` and
`replay` answer `RateLimitError` with `retry_after_seconds`, and REST answers 429 with
`Retry-After`. Showing SQL is not limited. Reconciliation is bounded by
`COSMOS_RECONCILE_MIN_INTERVAL` instead, not by this limit. See [the architecture](architecture.md#security).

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

## Ready-made prompts

The MCP server also lists three prompts (`prompts/list`, `prompts/get`), which Claude Desktop
and VS Code show as slash commands. Each one is a text template that tells the agent which
tools to call, in which order, and what to cite:

| Prompt | Arguments | What the agent does |
| --- | --- | --- |
| `why_did_it_change` | `metric`, `before`, `after` | `explain`, then `explain_change` for the two periods split by a few dimensions it picks from `list_members`, then presents the evidence: the split, the `query_id`s, and whether the contributions add up to the change. `before` must end before `after` starts; when the periods differ in length, the agent is told to say so |
| `explain_a_number` | `metric` | `explain`, then `show_sql`, then the caveats: health, last reconciliation, failing rule tests, row filters. For a metric that reads an earlier period or a window, the prompt names the time dimension and grain `show_sql` needs, such as `orders.ordered_at__month` |
| `kpi_review` | `period` | For each governed metric, the value in `period` and in the previous period, filtered on `<model>.<time_dimension>__day` (`>=` the first day, `<=` the last) like `explain_change`, plus the derived metric with the matching offset when one exists (`1 month` for a month, `3 months` for a quarter, `12 months` for a year); the change, the owner and the health, as a table |

`metric` is an exact metric (or measure) name of the loaded model, as `list_members` lists it.
A period is `2026-10` (a month), `2026-Q3` (a quarter), `2026` (a year) or
`2026-10-01..2026-10-15` (a range of days, both included); `kpi_review` compares a month,
quarter or year with the one before, and a range with the same number of days right before it.

Prompts carry no data, query nothing and grant nothing: the numbers come from the tool calls
the agent then makes, with the user's credential and row filters. They need the same
credential as the tools. Arguments are checked before they reach the text: an argument longer
than 200 characters, a name that is not a metric of the model or a period in another format is
refused with an invalid-params error, so a prompt cannot carry other instructions.

## Configuration files

The console's **Get started** page downloads ready-made files with this server's MCP address:

| Client | Save as | Where the token comes from |
| --- | --- | --- |
| Claude Code | `.mcp.json` in the project | `${COSMOS_API_KEY}`, from the environment |
| VS Code with GitHub Copilot | `.vscode/mcp.json` in the workspace | Asked once (`${input:cosmos-token}`) |
| Cursor | `.cursor/mcp.json` in the project | `${env:COSMOS_API_KEY}`, from the environment |

The files never hold a credential. Set `COSMOS_API_KEY` to your token or API key before you
start Claude Code or Cursor.

## Check that it works

On the console's **Get started** page, **Test the connection** asks a sample question over MCP
as you: the model's first verified question, or else its first metric. It uses the same
endpoint, tools, row filters and agent policies as an agent with your credential, and shows the
answer with its evidence, or the error an agent would get.

Or ask the agent a question that needs a metric. On the same page, the steps "Get a first
audited answer" and "Connect an AI agent" turn to done once the audit log has an answer, and
one over MCP.
