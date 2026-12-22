// Connect an agent (DEC-107): configuration files for agent clients, and the pieces of the
// "Test the connection" call over MCP that do not need a browser. Every helper here is pure and
// imports nothing, so `tests/test_console_agent_config.py` runs this file as it is with Node, and
// sends the very messages built here to a real MCP endpoint.

/**
 * Where the credential goes in a downloaded file: an environment variable the client reads when
 * it starts. A real token or API key never goes into a file the console builds.
 */
export const TOKEN_VARIABLE = "COSMOS_API_KEY";

/** The MCP protocol version the console asks for; the server answers with the one it speaks. */
export const PROTOCOL_VERSION = "2025-06-18";

/** The server's name in every client's configuration. */
const SERVER = "cosmos-semantic";

export type ClientId = "claude-code" | "vscode" | "cursor";

export interface ClientConfig {
  client: ClientId;
  /** Where the client reads the file, relative to the project or workspace folder. */
  path: string;
  /** The name the file is saved under. */
  file: string;
  content: string;
}

function json(value: unknown): string {
  return `${JSON.stringify(value, null, 2)}\n`;
}

/**
 * Configuration files for common agent clients, for the MCP address `mcpUrl`. None holds a
 * credential: Claude Code reads `${COSMOS_API_KEY}` from the environment, Cursor reads
 * `${env:COSMOS_API_KEY}`, and VS Code asks for the token once and keeps it out of the file.
 */
export function clientConfigs(mcpUrl: string): ClientConfig[] {
  return [
    {
      client: "claude-code",
      path: ".mcp.json",
      file: ".mcp.json",
      content: json({
        mcpServers: {
          [SERVER]: {
            type: "http",
            url: mcpUrl,
            headers: { Authorization: `Bearer \${${TOKEN_VARIABLE}}` },
          },
        },
      }),
    },
    {
      client: "vscode",
      path: ".vscode/mcp.json",
      file: "mcp.json",
      content: json({
        inputs: [
          {
            type: "promptString",
            id: "cosmos-token",
            description: "Cosmos Semantic token or API key",
            password: true,
          },
        ],
        servers: {
          [SERVER]: {
            type: "http",
            url: mcpUrl,
            headers: { Authorization: "Bearer ${input:cosmos-token}" },
          },
        },
      }),
    },
    {
      client: "cursor",
      path: ".cursor/mcp.json",
      file: "mcp.json",
      content: json({
        mcpServers: {
          [SERVER]: {
            url: mcpUrl,
            headers: { Authorization: `Bearer \${env:${TOKEN_VARIABLE}}` },
          },
        },
      }),
    },
  ];
}

/** A JSON-RPC request or notification of the MCP session the console opens. */
export interface RpcMessage {
  jsonrpc: "2.0";
  id?: number;
  method: string;
  params?: Record<string, unknown>;
}

export function initializeMessage(version: string): RpcMessage {
  return {
    jsonrpc: "2.0",
    id: 1,
    method: "initialize",
    params: {
      protocolVersion: PROTOCOL_VERSION,
      capabilities: {},
      clientInfo: { name: "cosmos-semantic-console", version },
    },
  };
}

export function initializedMessage(): RpcMessage {
  return { jsonrpc: "2.0", method: "notifications/initialized" };
}

export function toolCallMessage(id: number, tool: string, args: Record<string, unknown>): RpcMessage {
  return { jsonrpc: "2.0", id, method: "tools/call", params: { name: tool, arguments: args } };
}

/**
 * The JSON-RPC response with `id` from an MCP HTTP response body: plain JSON, or a server-sent
 * event stream whose `data:` lines carry the messages. Null when it is not there.
 */
export function rpcResponse(body: string, id: number): Record<string, unknown> | null {
  const messages: unknown[] = [];
  const trimmed = body.trim();
  if (trimmed.startsWith("{") || trimmed.startsWith("[")) {
    const parsed = JSON.parse(trimmed);
    messages.push(...(Array.isArray(parsed) ? parsed : [parsed]));
  } else {
    // One event per blank-line-separated block; its `data:` lines joined by line feeds.
    for (const block of body.split(/\r?\n\r?\n/)) {
      const data = block
        .split(/\r?\n/)
        .filter((line) => line.startsWith("data:"))
        .map((line) => line.slice(5).replace(/^ /, ""));
      if (!data.length) continue;
      try {
        messages.push(JSON.parse(data.join("\n")));
      } catch {
        /* not a JSON-RPC message */
      }
    }
  }
  for (const m of messages) {
    if (m && typeof m === "object" && (m as { id?: unknown }).id === id) return m as Record<string, unknown>;
  }
  return null;
}

export type ToolOutcome = { ok: true; value: Record<string, unknown> } | { ok: false; error: string };

/**
 * What a `tools/call` response says: the tool's result (its structured content, or the JSON in
 * its text), or the error. Cosmos tools report a refused request as `{error, detail}`, which
 * counts as an error here, like a JSON-RPC error or `isError`.
 */
export function toolOutcome(response: Record<string, unknown> | null): ToolOutcome {
  if (!response) return { ok: false, error: "no response from the MCP server" };
  const error = response.error as { message?: string } | undefined;
  if (error) return { ok: false, error: error.message ?? "MCP error" };
  const result = (response.result ?? {}) as {
    structuredContent?: Record<string, unknown> | null;
    content?: { type?: string; text?: string }[];
    isError?: boolean;
  };
  const text = result.content?.find((c) => c.type === "text")?.text;
  if (result.isError) return { ok: false, error: text ?? "the tool failed" };
  let value: unknown = result.structuredContent;
  if (value == null && text !== undefined) {
    try {
      value = JSON.parse(text);
    } catch {
      return { ok: false, error: text };
    }
  }
  if (!value || typeof value !== "object") return { ok: false, error: "the tool returned no result" };
  const v = value as Record<string, unknown>;
  if (typeof v.error === "string") return { ok: false, error: `${v.error}: ${String(v.detail ?? "")}`.trim() };
  return { ok: true, value: v };
}

/** The fields of a verified question's request that the MCP `query` tool takes. */
const QUERY_FIELDS = [
  "metrics",
  "dimensions",
  "filters",
  "metric_filters",
  "order_by",
  "limit",
  "as_of",
  "rules_as_of",
  "fill_periods",
];

export interface SampleQuestion {
  /** The verified question's text; null for the first-metric fallback (the console words it). */
  question: string | null;
  /** The verified question's id, when there is one. */
  id: string | null;
  metric: string;
  /** The arguments of the MCP `query` tool. */
  request: Record<string, unknown>;
}

/**
 * The question the test asks: the first verified question of the model (DEC-104), as an agent
 * would reuse it; else the first metric the caller can list, on its own. Null when there is none.
 */
export function sampleQuestion(
  verified: { id?: string; question?: string; request?: Record<string, unknown> }[] | null | undefined,
  metrics: { name: string }[] | null | undefined,
): SampleQuestion | null {
  for (const vq of verified ?? []) {
    const request = vq.request ?? {};
    const asked = request.metrics;
    if (!Array.isArray(asked) || !asked.length || typeof asked[0] !== "string") continue;
    const args: Record<string, unknown> = {};
    for (const field of QUERY_FIELDS) if (request[field] !== undefined) args[field] = request[field];
    return { question: vq.question ?? null, id: vq.id ?? null, metric: asked[0], request: args };
  }
  const first = (metrics ?? [])[0];
  if (!first) return null;
  return { question: null, id: null, metric: first.name, request: { metrics: [first.name] } };
}
